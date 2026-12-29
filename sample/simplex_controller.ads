package Simplex_Controller with SPARK_Mode is

   Safe_Min : constant := -100;
   Safe_Max : constant := 100;

   subtype Safe_State   is Integer range Safe_Min .. Safe_Max;
   subtype Command_Type is Integer range -50 .. 50;

   type Controller_Mode is (Complex, Baseline);

   --  Simple, verified fallback controller that steers the state back toward 0.
   function Baseline_Control (Current : Safe_State) return Command_Type
     with
       Post => (Current + Baseline_Control'Result) in Safe_State;

   --  Decision Module: accepts Complex_Cmd only if the predicted next state
   --  stays inside Safe_State; otherwise switches to Baseline_Control.
   procedure Step
     (Current     : in  Safe_State;
      Complex_Cmd : in  Command_Type;
      Output_Cmd  : out Command_Type;
      Active_Mode : out Controller_Mode)
     with
       Post =>
         (Current + Output_Cmd) in Safe_State
         and then
           (if (Current + Complex_Cmd) in Safe_State
            then Output_Cmd = Complex_Cmd and Active_Mode = Complex
            else Output_Cmd = Baseline_Control (Current)
              and Active_Mode = Baseline);

end Simplex_Controller;