with Ada.Command_Line;   use Ada.Command_Line;
with Ada.Text_IO;        use Ada.Text_IO;
with Simplex_Controller; use Simplex_Controller;

procedure Simplex is
   Current     : Safe_State;
   Complex_Cmd : Command_Type;
   Output_Cmd  : Command_Type;
   Active_Mode : Controller_Mode;
begin
   if Argument_Count /= 2 then
      Put_Line (Standard_Error, "Usage: simplex <current> <complex_cmd>");
      Set_Exit_Status (Failure);
      return;
   end if;

   Current     := Safe_State'Value (Argument (1));
   Complex_Cmd := Command_Type'Value (Argument (2));

   Step (Current, Complex_Cmd, Output_Cmd, Active_Mode);

   Put_Line (Command_Type'Image (Output_Cmd) & " " &
             Controller_Mode'Image (Active_Mode));
end Simplex;