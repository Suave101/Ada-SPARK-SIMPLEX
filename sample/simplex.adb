with Ada.Command_Line;   use Ada.Command_Line;
with Ada.Text_IO;        use Ada.Text_IO;
with Simplex_Controller; use Simplex_Controller;

procedure Simplex is
   Current       : Safe_State;
   Complex_Cmd   : Command_Type;
   Complex_Valid : Boolean := True;
   Output_Cmd    : Command_Type;
   Active_Mode   : Controller_Mode;
begin
   if Argument_Count /= 2 then
      Put_Line (Standard_Error, "Usage: simplex <current> <complex_cmd>");
      Set_Exit_Status (Failure);
      return;
   end if;

   --  The current state is trusted input to the baseline controller, so there
   --  is no safe command to give if it is invalid.
   begin
      Current := Safe_State'Value (Argument (1));
   exception
      when Constraint_Error =>
         Put_Line (Standard_Error,
                   "Error: current state must be an integer from " &
                   Integer'Image (Safe_Min) & " to" &
                   Integer'Image (Safe_Max));
         Set_Exit_Status (Failure);
         return;
   end;

   --  The complex command is untrusted: if it is malformed or out of range,
   --  fall back to the baseline controller.
   begin
      Complex_Cmd := Command_Type'Value (Argument (2));
   exception
      when Constraint_Error =>
         Complex_Valid := False;
   end;

   if Complex_Valid then
      Step (Current, Complex_Cmd, Output_Cmd, Active_Mode);
   else
      Output_Cmd  := Baseline_Control (Current);
      Active_Mode := Baseline;
   end if;

   Put_Line (Command_Type'Image (Output_Cmd) & " " &
             Controller_Mode'Image (Active_Mode));
end Simplex;